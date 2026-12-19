"""SC9 (#1110): every verb that moves the plate is refused while the machine's zeros are doubted, an Enable hold stands or the G474 is in fault, and
nothing moves. The verbs are the verb table's rows that need the machine on, so a new one has to be given its command here."""

import asyncio
import json
from typing import Any, cast

import numpy as np
import pytest

from host.contract import verbs
from host.session.host import Hold
from tests.helpers import routine_cmd
from tests.realws import claimed_ws, emu_server, enable_on, home_on, next_msg, run, until
from tests.waiting import Budget

# the rows that need power on and move nothing by themselves
MOVES_NOTHING = {
    "script.pause": "holds the run where it stands",
    "target": "names the point of a running trial: with none there is nothing to drive",
    "script.resume": "a case of its own below: it needs a paused run",
}
MARK = "SC9-unsafe"


def commands(z: float) -> dict[str, dict]:
    """verb -> one command of it that the machine would take at home while safe (`z`: home's height, mm)."""
    return {
        "move": {"type": "move", "target": [0, 0, z + 4, 0, 0, 0], "speed": 1.0},
        "script": routine_cmd(params={"secs": 1.5, "taper": 0.5}),
        "stream": {"type": "stream", "target": [0, 0, z + 2, 0, 0, 0]},
        "mode": {"type": "mode", "mode": "balance", "secs": 10},
        "park": {"type": "park"},  # (last: a park that is taken releases the drives)
    }


def test_every_row_that_needs_the_machine_on_has_a_case():
    on = {v.name for v in verbs.rows() if v.power == "on"}
    assert on == set(commands(0.0)) | set(MOVES_NOTHING)


def doubt(live) -> None:
    live.session.machine.zeros_injected = f"zeros are doubted: {MARK}"


def hold_enable(live) -> None:
    live.session.machine.hold_enable = f"turn_doubt: {MARK}"


def make_safe(live) -> None:
    live.session.machine.zeros_injected = live.session.machine.hold_enable = None


async def inject_fault(ws, live) -> None:
    """`power inject`, asked again while the plate still settles from the way home (the G474 takes it at rest only)."""
    budget, asked = Budget(30), None
    while live.session.status().state != "fault":
        assert not budget.out(), "no fault within 30 s"
        if asked is None or asked.out():
            await ws.send_str(json.dumps({"type": "power", "action": "inject"}))
            asked = Budget(1.0)
        await asyncio.sleep(0.05)


async def answer(ws, cmd: dict) -> str:
    await ws.send_str(json.dumps(cmd))
    try:
        return (await next_msg(ws, "refused", re=cmd["type"], timeout=60))["message"]
    except AssertionError as e:
        return f"ACCEPTED ({e})"


def test_link_inject_names_the_missing_daemon_injector_in_every_power_state():
    async def go():
        async with emu_server(booted=True) as (ws_client, hub, live):
            ws, _ = await claimed_ws(ws_client, hub)

            async def refused_in(state):
                assert live.session.status().state == state
                for mode in ("drop", "delay", "repeat"):
                    said = await answer(ws, {"type": "link", "action": "inject", "mode": mode, "secs": 0.1})
                    assert "no TARGET fault injector on the rtcore daemon" in said and "#1561" in said, (
                        state,
                        mode,
                        said,
                    )
                    assert live.session.status().state == state

            await until(lambda: live.session.status().state == "stopped", 30)
            await refused_in("stopped")
            await ws.send_str(json.dumps({"type": "power", "action": "release"}))
            await until(lambda: live.session.status().state == "off", 30)
            await refused_in("off")
            await enable_on(ws, live, 30)
            await refused_in("on")
            await home_on(ws, live)
            await inject_fault(ws, live)
            await refused_in("fault")
            await ws.close()

    run(go(), 600)


@pytest.mark.parametrize("make_unsafe", [doubt, hold_enable], ids=["zeros doubted", "enable held"])
def test_no_verb_moves_the_plate_in_an_unsafe_state(make_unsafe):
    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            a, _ = await claimed_ws(c, hub)
            await enable_on(a, live, 30)
            await home_on(a, live)
            z = float(live.session.ready()[0].home[2])
            cases = commands(z)
            live.stage_max = (
                "S1"  # (a balance trial with no camera: else it is refused for the deploy's stage, not for this)
            )
            make_unsafe(live)
            moved = {}
            for name, cmd in cases.items():
                before = live.session.host.setpoint.copy()
                said = await answer(a, cmd)
                if (
                    MARK not in said
                    or not isinstance(live.session.host.mode, Hold)
                    or not np.allclose(live.session.host.setpoint, before)
                ):
                    moved[name] = said[:200]
                    await a.send_str(json.dumps({"type": "stopScript"}))
                    await until(lambda: isinstance(live.session.host.mode, Hold) and live.started_by is None, 60)
                    if name != "park":  # (from home again, else the next verb is refused for the plate's place)
                        make_safe(live)
                        await home_on(a, live)
                        make_unsafe(live)
            assert not moved, moved
            await a.close()

    run(go(), 600)


@pytest.mark.parametrize("make_unsafe", [doubt, hold_enable], ids=["zeros doubted", "enable held"])
def test_a_paused_run_is_not_resumed_in_an_unsafe_state(make_unsafe):
    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            a, _ = await claimed_ws(c, hub)
            await enable_on(a, live, 30)
            await home_on(a, live)
            await a.send_str(json.dumps(routine_cmd(params={"secs": 6.0, "taper": 1.0})))
            await next_msg(a, "frame", timeout=90, mode="script")
            await a.send_str(json.dumps({"type": "script", "action": "pause"}))
            await until(lambda: not cast(Any, live.session.host.mode).progress.want, 60)
            make_unsafe(live)
            said = await answer(a, {"type": "script", "action": "resume"})
            assert MARK in said, said
            await a.close()

    run(go(), 300)


def test_no_verb_moves_the_plate_in_a_fault():
    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            a, _ = await claimed_ws(c, hub)
            await enable_on(a, live, 30)
            await home_on(a, live)
            cases = commands(float(live.session.ready()[0].home[2]))
            await inject_fault(a, live)
            taken = {name: said[:200] for name, cmd in cases.items() if "ACCEPTED" in (said := await answer(a, cmd))}
            assert not taken, taken
            assert live.session.status().state == "fault"
            await a.close()

    run(go(), 600)
