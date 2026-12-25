"""Safety reader 2's probe: the emulated hub through Go, a routine, balance, Stop and Enable: how often the zeros are told, and whether the daemon's
trim is the host's at the end of each."""

import asyncio
import os
import sys
import tempfile

import numpy as np

sys.path.insert(0, ".")
os.environ.setdefault("SP2_STATE_DIR", tempfile.mkdtemp())
os.environ.setdefault("SP2_ROUTINES_DIR", tempfile.mkdtemp())

from host import client as hc  # noqa: E402
from host.served import rtrun  # noqa: E402
from kin.lash import LashIK  # noqa: E402

from tests.realws import emu_server, run, until  # noqa: E402
from tests.test_real_client import client_url, enable_when_allowed, move_home, off_loop  # noqa: E402

told: list = []
orig = rtrun.RtRunner._tell


def spy(self, client, cmd, row, *params):
    ok = orig(self, client, cmd, row, *params)
    if cmd == rtrun.CAL_ZERO:
        told.append((ok, params[0]["cal"]))
    return ok


rtrun.RtRunner._tell = spy
CAL = np.radians([0.9, -0.7, 1.2, 0.4, -1.1, 0.6])
BACKLASH = np.radians([0.8, 2.3, 1.1, 1.6, 0.9, 2.0])


async def go():
    async with emu_server(booted=True, camera="emu") as (c, hub, live):
        live.stage_max = "S2"
        cl = await off_loop(hc.Client, client_url(c))

        def say(what):
            h = live.session.host
            with live.session.runner.lock:
                want = np.asarray(h.trim_target(), float)
                q, _ = h.ik.reach(h.setpoint.copy())
                mode, frozen = type(h.mode).__name__, h.trim_frozen
            st = live.session.status()
            off = np.degrees(np.asarray(st.q) + want - np.asarray(q))
            gap = np.degrees(np.asarray(told[-1][1]) - want) if told and told[-1][1] is not None else None
            print(f"{what:28s} {st.state:8s} {mode:12s} frozen {frozen!s:5s} told {len(told):3d}  plate's cranks off {np.abs(off).max():.3f} deg"
                  f"  last told off the host's {np.nan if gap is None else np.abs(gap).max():.4f} deg", flush=True)

        try:
            await off_loop(cl.claim)
            with live.session.runner.lock:
                live.session.host.cal = CAL.copy()
                live.session.host.lash = LashIK(live.session.host.ik, BACKLASH)
            await asyncio.sleep(1)
            say("claimed, zeros set")
            await enable_when_allowed(cl)
            say("enabled")
            await move_home(cl, live)
            say("home")
            for z in (15.0, 0.0):
                t = list(live.session.ready()[0].home)
                t[2] += z
                await off_loop(cl.command, {"type": "move", "target": t, "speed": 1.0})
                await asyncio.sleep(0.5)
                await until(lambda: live.started_by is None, 60)
                say(f"Go z {z}")
            await until(lambda: live.session.report()["camera"]["state"] == "live", 60)
            await off_loop(cl.command, {"type": "sim", "action": "drop", "xy": [0, 0], "height": 0, "v": [0, 0]})
            await off_loop(cl.command, {"type": "mode", "mode": "balance", "secs": 20})
            await asyncio.sleep(8)
            say("balance 8 s")
            t = list(live.session.ready()[0].home)
            t[2] += 15
            await off_loop(cl.command, {"type": "mode", "mode": "idle"})
            await asyncio.sleep(2)
            say("balance ended")
            await off_loop(cl.command, {"type": "move", "target": t, "speed": 1.0})
            await asyncio.sleep(0.6)
            await off_loop(cl.command, {"type": "power", "action": "stop"})
            await asyncio.sleep(2)
            say("stopped")
            await enable_when_allowed(cl)
            await move_home(cl, live)
            say("enabled again, home")
        finally:
            await off_loop(cl.close)
    print("told in all", len(told))


run(go(), 280)
