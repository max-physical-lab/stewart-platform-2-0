"""Proof only: one client says `park --after 0` under its hold, ends the hold and leaves, all on one connection, on the emulated machine."""

import asyncio
import json

import pytest

from host.served import realmove
from host.session import leasing

from tests.realws import emu_server, next_msg, run, until
from tests.test_keeper_winddown import _own_state, machine_on, wound_down  # noqa: F401


async def said(c, live, *msgs):
    b = await c.ws_connect("/ws?role=agent&hold=j1")
    await next_msg(b, "hello", 120)
    for m in msgs:
        await b.send_str(json.dumps(m))
    return b


TAKE = {"type": "hold", "why": "a proof", "who": "me", "ttl_s": 4}


@pytest.mark.usefixtures("patient_emulator")
def test_let_go(tmp_path):
    async def go():
        async with emu_server(booted=True) as (c, hub, _):
            live = await machine_on(c, hub)
            b = await said(c, live, {**TAKE, "ttl_s": 600}, {"type": "park", "after": 0})
            await until(lambda: live.idle.hold_id == "j1" and live.idle.after == 0, 30)
            await b.send_str(json.dumps({"type": "hold", "action": "release"}))
            await b.close()
            await wound_down(live)

    run(go(), 400)


@pytest.mark.usefixtures("patient_emulator")
def test_ran_out(tmp_path):
    async def go():
        async with emu_server(booted=True) as (c, hub, _):
            live = await machine_on(c, hub)
            b = await said(c, live, TAKE, {"type": "park", "after": 0})
            await until(lambda: live.idle.hold_id == "j1" and live.idle.after == 0, 30)
            await b.close()
            await until(lambda: live.idle.hold_id is None, 60)
            moved = []
            for _ in range(200):
                m = live.session.host.mode
                if isinstance(m, realmove.Go):
                    moved.append(m.park)
                await asyncio.sleep(0.05)
            print("RANOUT moved", len(moved), "pinned", live.idle.pinned, "worker", live.idle.worker)
            assert not moved and live.idle.pinned == leasing.RAN_OUT and live.idle.worker is None
            assert live.session.status().state == "on"

    run(go(), 400)
