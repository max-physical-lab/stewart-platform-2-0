"""The ball-id programme on the emulated hub (`mode balance --test ID`): the host plays it, and the card
read from its recording (evals/ballid.py `card_from_hub`, the way `--hub` reads it) tells two balls
of clearly different k apart, and a heavy-sided ball's offset. ID is no level: the hub's verdict on the
path is not the card's gate, so a `Fail` from the trial (its marks missed) still gives the recording."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, cast

import pytest

from bench import inputs
from control import ballid
from evals.ballid import card_from_hub
from host import client as hc
from host.client.envelope import Fail
from host.client.trials import run_trial

from tests import built
from tests.realws import emu_server, run, until
from tests.test_real_client import client_url, enable_when_allowed, off_loop

SECS = 20.0  # s of programme (the hub's is ballid.SECS=60; at the emulator's quarter speed 20 s is a minute)


@pytest.fixture(autouse=True)
def _short(monkeypatch, tmp_path):
    built.ball_lag_path()
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(ballid, "SECS", SECS)


async def on_the_plate(c, live) -> hc.Client:
    """A client that leads the enabled machine, a ball at rest 50 mm out (as tests/test_balltest_emu.py)."""
    cl = await off_loop(hc.Client, client_url(c))
    await off_loop(cl.claim)
    await enable_when_allowed(cl)
    await until(lambda: live.session.report()["camera"]["state"] == "live", 60)
    await off_loop(cl.command, {"type": "sim", "action": "place", "xy": [50, 0]})
    return cl


async def played_id(c, live) -> dict[str, Any]:
    """One ID run through the client, its trial result whether the hub's marks passed it or not."""
    cl = await on_the_plate(c, live)
    try:
        try:
            return cast(
                dict[str, Any],
                await off_loop(
                    run_trial,
                    cl,
                    {"type": "mode", "mode": "balance", "test": "ID", "seed": 0, "record": "bid"},
                    60.0,
                ),
            )
        except Fail as e:  # (the path's marks are no level for ID; the recording is still made)
            return cast(dict[str, Any], e.result)
    finally:
        await off_loop(cl.close)


def read(said: str) -> tuple[float, float]:
    """(k, heavy side mm; 0 where none is told) parsed off a card."""

    def num(pattern: str) -> float:
        m = re.search(pattern, said)
        assert m is not None, said
        return float(m.group(1))

    return num(r"k = ([0-9.]+) ±"), 0.0 if "heavy side none told" in said else num(r"heavy side ([0-9.]+) ±")


@pytest.mark.parametrize(
    ("ball", "k_in", "heavy_in"),
    [
        ("tennis:relief=0,steep=0,k=0.4", (0.0, 0.52), None),
        ("tennis:relief=0,steep=0,k=0.667", (0.56, 1.0), None),
        ("tennis:relief=0,steep=0,k=0.55,heavy=0.002", (0.40, 0.70), (1.0, 3.0)),
    ],
    ids=["solid", "thin shell", "2 mm heavy side"],
)
def test_the_card_off_the_emulated_hub_tells_what_the_ball_is(monkeypatch, ball, k_in, heavy_in):
    """Read on a Mac that is not the hub's: no recording of that name is found on it."""
    monkeypatch.setattr(inputs, "tape_file", lambda name: Path("/not-this-mac") / name)

    async def go():
        async with emu_server(booted=True, camera="emu", ball=ball) as (c, hub, live):
            out = await played_id(c, live)
            return out, await off_loop(card_from_hub, client_url(c), "bid")

    out, said = run(go(), 500)
    assert out["trial"]["test"]["test"] == "ID", out["trial"]
    k, heavy = read(said)
    assert k_in[0] < k < k_in[1], said
    assert heavy_in is None or heavy_in[0] < heavy < heavy_in[1], said
