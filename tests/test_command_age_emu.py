"""A balance whose commands stop reaching the plate, on the emulated machine through the hub, the daemon and the board: the daemon's telemetry says the
age of the command the plate is left with, the host writes the expired stream down (#1876), the balance ends in the hold with power with a cause that
names the age, its recording carries the age tick by tick for bench.ballrun to report, and the next balance runs (host/served/cmdage.py)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from bench import ballrun
from host.served.rtrun import POSE_TTL_S
from host.session.basicmodes import Hold
from host.session.modes import Balance
from tests import built
from tests.realws import emu_server, enable_on, next_msg, run, until


@pytest.fixture(autouse=True)
def _fresh_ball_lag():
    built.ball_lag_path()  # Balance is refused without it


def _allowed_ms(live: Any) -> float | None:
    """How old the balance's command may be, once it is under way (not on its way home, nor ending) and has seen the ball; None: not yet."""
    mode = live.session.host.mode
    margin = mode.loop_margin() if isinstance(mode, Balance) and mode.ball is not None else None
    return None if margin is None else margin.max_command_age_s * 1e3


def test_a_balance_no_command_of_which_reaches_the_plate_ends_in_the_hold_with_power_and_says_how_old_its_command_was(
    tmp_path: Path, monkeypatch, capsys
):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    unsent: list[Any] = []
    bounds: list[float] = []

    async def go():
        async with emu_server(booted=True, camera="emu") as (c, hub, live):
            live.stage_max = "S2"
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
            await until(lambda: _allowed_ms(live), 120)
            bound = _allowed_ms(live)
            assert bound is not None
            bounds.append(bound)
            t0 = s.host.t
            await until(lambda: s.host.t > t0 + 1.5, 60)
            stats = link.stats
            assert _allowed_ms(live) == bound and stats["aim_age_ms"] < bound and stats["stream_expired"] is False, (
                stats
            )
            assert link.log.events("rt_stream_expired") == [], "a stream that is fed was written down as run out"

            with monkeypatch.context() as cut:
                cut.setattr(link.client, "send_pose_target", lambda pose, ttl_s: unsent.append(pose))
                why = (await next_msg(a, "trial", timeout=120))["ended"]
            assert "ms old" in why and f"{bound:.0f} ms" in why and "no newer command reached the plate" in why, why
            assert (await next_msg(a, "recorded", timeout=180))["name"] == "late"
            assert unsent and isinstance(s.host.mode, Hold) and s.runner.tripped is None
            assert s.status().state == "on" and set(s.status().drives) == {"on"}  # held, with power
            assert [e["why"] for e in link.log.events("watchdog_hold")] == [why]
            (row,) = link.log.events("rt_stream_expired")
            assert (row["total"], row["new"]) == (1, 1) and row["aim_age_ms"] > 1e3 * POSE_TTL_S, row

            await a.send_str(json.dumps({"type": "mode", "mode": "balance", "secs": 2}))
            assert (await next_msg(a, "trial", timeout=120))["ended"] == "done"
            await a.close()

    run(go(), 500)
    capsys.readouterr()
    ballrun.main(["late"])
    lag = json.loads(capsys.readouterr().out)["lag"]
    assert (
        lag["median_ms"] < 50.0 and lag["max_ms"] > 500.0 and lag["allowed_ms"] == pytest.approx(bounds[0], abs=0.1)
    ), lag
    assert lag["over_longest_s"] == lag["over_s"] > 0.5, lag  # (the one stretch the stall made)
