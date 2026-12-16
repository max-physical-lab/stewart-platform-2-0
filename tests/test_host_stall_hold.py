"""#945: a stall of the hub is a hold, not a fault. The hub (Python, on a shared laptop) stands still for 400 ms (link time) in the middle of a Move: the G474 holds
the last targets (host_quiet in its HEALTH), nothing faults, and the Move goes on and lands by itself when the hub is back, with nobody touching anything.
The stall is `RealMachine.send` doing nothing (what a tick that did not run, or a `send` that refused a stale STATUS, both are to the board: no TARGET)."""

import asyncio
import json
import threading

import numpy as np

from host.machine.realmachine import RealMachine
from host.served import realframe, realscripts
from tests.realws import SCALE, emu_server, enable_on, next_msg, run, until

STALL_LINK_S = 0.4  # past the old 250 ms fault (a stall of any length is a hold: #953)
RELEASE_LINK_S = 5.8  # the old timed release (#945), which no longer exists


def test_a_400_ms_stall_in_the_middle_of_a_move_is_a_hold_and_the_move_lands_by_itself(monkeypatch):
    quiet, send = threading.Event(), RealMachine.send
    monkeypatch.setattr(RealMachine, "send", lambda self, q, t=None: None if quiet.is_set() else send(self, q, t))

    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            a = await c.ws_connect("/ws")
            me = (await next_msg(a, "hello"))["you"]
            await a.send_str(json.dumps({"type": "claim"}))
            await until(lambda: hub.lease.holder == me)
            await enable_on(a, live, 60)
            home = np.asarray(live.session.ready()[0].home, float)
            target = home + np.array([0, 0, 6.0, 0, 0, 0])  # (mm: well away from home)
            await a.send_str(json.dumps({"type": "move", "target": target.tolist(), "speed": 0.2}))
            await until(
                lambda: (realscripts.home_offset(live.session) or 0.0) > 0.3 and live.started_by is not None, 120
            )  # moving
            m = live.session.machine
            quiet.set()
            await asyncio.sleep(STALL_LINK_S / SCALE)  # wall s: the emulated link runs at SCALE of wall time
            await until(
                lambda: realframe.frame(live)["host"]["power"]["quiet"], 60
            )  # (a loaded machine runs the link clock behind)
            held = m.status()
            assert held.state == "on" and not held.fault, held  # no fault: the drives hold
            assert (
                realframe.frame(live)["host"]["power"]["quiet"] is True
            )  # an agent sees the quiet host live, with no console
            health = [h for _, h in m.link.health()]
            assert health and health[-1].quiet is not None and health[-1].quiet[1] == 1, health[
                -1:
            ]  # the board says host_quiet
            quiet.clear()
            await until(lambda: m.link.health()[-1][1].quiet[1] == 0, 60)  # it noticed the host back by itself
            await until(lambda: live.started_by is None, 240)  # the Move ran to its end
            st = m.status()
            assert st.state == "on" and not st.fault, st
            last = m.link.health()[-1][1].quiet
            assert last[0] == 1 and last[1] == 0 and last[2] >= 300, (
                last
            )  # one stall, over, the longest it came back from
            assert (realscripts.home_offset(live.session) or 0.0) > 0.3  # and it stands at the target, away from home
            await a.close()

    run(go(), 400)


def test_a_host_silent_for_ever_stays_enabled_and_says_so_until_the_host_is_back(monkeypatch):
    """#945, #953: no timer lets the drives go: well past the old 5.8 s release time the machine is still `on`, holding where it stands, and what an agent reads
    (the frame's power.quiet and power.why) says what it is doing and what ends it; the next TARGET clears both."""
    quiet, send = threading.Event(), RealMachine.send
    monkeypatch.setattr(RealMachine, "send", lambda self, q, t=None: None if quiet.is_set() else send(self, q, t))

    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            a = await c.ws_connect("/ws")
            me = (await next_msg(a, "hello"))["you"]
            await a.send_str(json.dumps({"type": "claim"}))
            await until(lambda: hub.lease.holder == me)
            await enable_on(a, live, 60)
            m = live.session.machine
            assert realframe.frame(live)["host"]["power"]["why"] is None
            q0 = m.status().q.copy()
            quiet.set()
            await asyncio.sleep(2 * RELEASE_LINK_S / SCALE)  # wall s: twice the old release time of link time
            st = m.status()
            assert st.state == "on" and not st.fault and np.abs(st.q - q0).max() < 0.05, (
                st
            )  # still enabled, still where it stood
            power = realframe.frame(live)["host"]["power"]
            assert (
                power["quiet"] is True and power["state"] == "on" and power["why"] and "not released" in power["why"]
            ), power
            quiet.clear()
            await until(
                lambda: realframe.frame(live)["host"]["power"]["why"] is None, 60
            )  # the host is back: both clear
            assert m.status().state == "on"
            await a.close()

    run(go(), 600)
