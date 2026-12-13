"""A hub that sends the G474 nothing with the drives on says so in its log, with who was where and what the machine was doing (#945): the board
holds from 250 ms of that silence (host_quiet) at the measured pose, for ever (#953), whether the tick was late or `send` refused on a stale STATUS, so the watch is on the silence itself."""

import asyncio
import json
import threading

from host.machine.realmachine import RealMachine
from tests.realws import emu_server, enable_on, next_msg, run, until

QUIET_S = 0.4  # wall s of no TARGET: 0.1 s of the emulated link's (a quarter of wall time), inside the G474's budget


def test_a_silence_towards_the_board_is_logged_with_the_machines_picture(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    quiet, send = threading.Event(), RealMachine.send
    monkeypatch.setattr(RealMachine, "send", lambda self, q, t=None: None if quiet.is_set() else send(self, q, t))

    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            a = await c.ws_connect("/ws")
            me = (await next_msg(a, "hello"))["you"]
            await a.send_str(json.dumps({"type": "claim"}))
            await until(lambda: hub.lease.holder == me)
            await enable_on(a, live, 60)
            await asyncio.sleep(1.0)
            quiet.set()
            await asyncio.sleep(QUIET_S)
            quiet.clear()
            log = live.session.log
            silences = lambda: [e for e in log.events("thread_stall") if e["thread"] == "target"]
            await until(lambda: silences() and log.events("stall_context"), 30)
            worst = max(silences(), key=lambda e: e["ms"])
            assert worst["ms"] >= QUIET_S * 700 and worst["stacks"] and "majflt" in worst, worst
            assert log.events("stall_context")[0]["threads"]
            await a.close()

    run(go(), 200)
