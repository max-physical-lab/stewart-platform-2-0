"""Proof only, never for main (#1968): leg 2 falls silent while it turns, then a cold agent follows `next` after the Stop."""

import asyncio
import json
import math
import os

import numpy as np

from host.cal.calibrate import HOME
from host.safety import powerview
from host.session import ready
from tests.realws import emu_server, run, until
from tests.test_fault_matrix_emu import client, follow_next, healthy, seen, settled, status

RULE, CABLE, CAMERA = os.environ["RULE"], os.environ["CABLE"], os.environ["CAMERA"]


def _old(enc):
    mag = np.abs(enc.qd)
    if (np.isfinite(enc.t) & ~np.isfinite(mag)).any():
        return math.inf
    mag = mag[np.isfinite(mag)]
    return float(mag.max()) if mag.size else None


def say(word, **kw):
    print(word, json.dumps(kw, default=str, ensure_ascii=False), flush=True)


def test_way_back(monkeypatch):
    if RULE == "old":
        monkeypatch.setattr(powerview, "fastest_crank", _old)
        monkeypatch.setattr(ready, "fastest_crank", _old)

    async def go():
        async with emu_server(booted=True, scale=1.0, camera=None if CAMERA == "none" else CAMERA) as (c, _hub, live):
            port, clock, s = c.port, live.session.clock, live.session
            first = await settled(port, clock, 60.0, lambda x: healthy(x) or "power enable" in x["next"])
            x, ran = await follow_next(port, clock, first)
            assert healthy(x), (seen(x), ran)
            await asyncio.sleep(3.0)
            move = asyncio.create_task(client(port, f"move --target 0,0,{float(HOME[2]) + 8},0,0,0 --speed 0.3"))
            await until(lambda: abs(s.host.enc.qd[2]) > 0.1, 60)
            s.emulator.command("fault 2 mute")
            say("CUT", qd=np.round(s.host.enc.qd, 3).tolist(), board=s.machine.status().state)
            await asyncio.sleep(1.5)
            if CABLE == "back":
                s.emulator.command("fault 2 mute off")
            m = await move
            say("MOVE", ok=m["ok"], error=m.get("error"))
            say("FAULT", **seen(await status(port)))
            doc = await client(port, "power stop")
            say("STOP", ok=doc["ok"], error=doc.get("error"))
            await asyncio.sleep(3.0)
            x = await status(port)
            say("STOPPED", **seen(x), qd=np.round(s.host.enc.qd, 3).tolist(), reads=np.isfinite(s.host.enc.t).tolist(), qok=bin(s.machine.qok))
            if CABLE == "cut":
                x, ran = await follow_next(port, clock, x)
                say("STILL CUT", ran=ran, end=seen(x), board=s.machine.status().state)
                s.emulator.command("fault 2 mute off")
                await asyncio.sleep(3.0)
                x = await status(port)
            x, ran = await follow_next(port, clock, x)
            say("BACK" if healthy(x) else "NOT BACK", rule=RULE, cable=CABLE, camera=CAMERA, ran=ran, end=seen(x), why=str(s.waiting))
            if healthy(x):
                m = await client(port, f"move --target 0,0,{float(HOME[2]) + 4},0,0,0 --speed 0.3")
                say("MOVES", ok=m["ok"], error=m.get("error"))
            assert healthy(x) is (RULE == "new")

    run(go(), 900)
