"""The served machine's Stream and ranges on the simulation's wall (host/served/realwall.py), through the ws on the emulator: the sliders' ranges
answer (they were SIM-only: no bands on the real machine, 11-30), a stream target inside the space is followed, and one past the wall is
followed only to where the walk stopped (the frame's `limit` says why), never into a part."""

import json

import aiohttp
import numpy as np

from host.cal.calibrate import HOME

from tests.realws import claimed_ws, emu_server, enable_on, frame_where, next_msg, run, until
from tests.waiting import patient


async def start_stream(ws, target) -> None:
    """A stream started toward `target`, once the frames say the host follows it. A start is certified from where the host rests and refused if
    the plate moved meanwhile (host/served/reallive.py drive), as it does while `mode stream`'s hold settles: sent again then, as a page's
    next target is. Any other refusal fails here in the hub's words."""

    async def taken() -> bool:
        while True:
            f = await ws.receive()
            assert f.type == aiohttp.WSMsgType.TEXT, f"the socket closed (code {f.data}) before the stream started"
            m = json.loads(f.data)
            if m.get("type") == "refused" and m.get("re") == "stream":
                assert "the machine moved while it was certified" in m["message"], m["message"]
                return False
            if (
                m.get("type") == "frame"
                and (st := m["host"]["stream"]) is not None
                and np.allclose(st["target"], target)
            ):
                return True

    while True:
        await ws.send_str(json.dumps({"type": "stream", "target": target}))
        if await patient(taken(), 60):
            return


def test_ranges_answer_and_a_stream_stops_at_the_wall():
    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            a, me = await claimed_ws(c, hub)
            home = [float(x) for x in HOME]
            await a.send_str(json.dumps({"type": "ranges", "pose": home}))
            r = await next_msg(a, "ranges", timeout=120)
            assert len(r["lo"]) == 6 and len(r["hi"]) == 6 and r["lo"][2] < home[2] < r["hi"][2]
            await enable_on(a, live, 30)
            wall = live.wall
            assert wall is not None  # (the platform rig's: host/served/realbuild.py attach)
            await a.send_str(json.dumps({"type": "mode", "mode": "stream"}))
            await until(lambda: live.session.mode == "stream", 30)
            up = [home[0], home[1], home[2] + 5.0, 0, 0, 0]
            await start_stream(a, up)
            await until(lambda: abs(live.session.host.setpoint[2] - up[2]) < 0.05, 60)
            far = [home[0] + 500.0, home[1], home[2] + 5.0, 0, 0, 0]  # far past the wall in x
            await a.send_str(json.dumps({"type": "stream", "target": far}))
            f = await next_msg(a, "frame", timeout=60, has=None)
            await until(lambda: wall.limit is not None, 60)
            await until(lambda: not wall.walking, 60)
            x = float(live.session.host.setpoint[0])
            assert x < home[0] + 500.0 - 1.0 and np.isfinite(x)  # stopped short: never followed past the wall
            f = await frame_where(
                a, lambda fr: fr["host"]["limit"] is not None, timeout=30
            )  # (frames queued before the wait say none yet)
            assert "walking" in f["host"]
            await a.close()

    run(go(), 400)
