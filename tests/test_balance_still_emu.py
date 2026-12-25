"""The plate stands still under a ball that is held (#2009): on the served machine, whose commands and frames are as old as the real one's."""

from __future__ import annotations

from typing import Any

import pytest

from evals.servedbalance import read
from host.client.trials import run_trial
from host.served import runbundle

from tests import built
from tests.realws import emu_server, run
from tests.test_balltest_emu import on_the_plate
from tests.test_real_client import off_loop

SECS = 14.0  # s of balancing: a swing starts in the first 2 to 4 s or not at all


@pytest.mark.parametrize("ball", [3, 4])
def test_a_plate_that_holds_a_tennis_ball_at_the_centre_does_not_swing(ball, tmp_path, monkeypatch):
    """Two of the balls under which it swung 5 to 7 deg at 2 to 3 Hz for as long as it held them."""
    built.ball_lag_path()
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))

    async def go():
        async with emu_server(booted=True, camera="emu", truth=f"tennis:relief_seed={ball}") as (c, _hub, live):
            cl = await on_the_plate(c, live)
            try:
                await off_loop(cl.command, {"type": "sim", "action": "place", "xy": [0, 0]})
                out: dict[str, Any] = await off_loop(
                    run_trial, cl, {"type": "mode", "mode": "balance", "secs": SECS, "record": "still"}, 60.0
                )
            finally:
                await off_loop(cl.close)
        assert out["trial"]["ended"] == "done", out["trial"]

    run(go(), 500)
    got = read(runbundle.tape_file("still"), SECS)
    assert got["sway_deg"] < 1.0 and got["rms_mm"] < 10.0, got
