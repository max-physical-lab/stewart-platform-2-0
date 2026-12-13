"""#945: a stall of the hub is a hold, not a fault. The hub (Python, on a shared laptop) stands still for 400 ms (link time) in the middle of a Move: the G474 holds
the last targets (host_quiet in its HEALTH), nothing faults, and the Move goes on and lands by itself when the hub is back, with nobody touching anything.
The stall is `RealMachine.send` doing nothing (what a tick that did not run, or a `send` that refused a stale STATUS, both are to the board: no TARGET)."""

import asyncio
import json
import threading
from typing import Any, cast

import numpy as np

from host.machine import silence
from host.machine.realmachine import RealMachine
from host.served import realframe, realhold, realscripts
from host.session import modegate
from tests.realws import SCALE, emu_server, enable_on, next_msg, run, until

STALL_LINK_S = 0.4  # past the old 250 ms fault, short of the release (fw_cfg.h FW_USB_RELEASE)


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
            target = home + np.array([0, 0, 0.01, 0, 0, 0])
            await a.send_str(json.dumps({"type": "move", "target": target.tolist(), "speed": 0.2}))
            await until(lambda: (realscripts.home_offset(live.session) or 0.0) > 0.3 and live.started_by is not None, 120)  # moving
            m = live.session.machine
            quiet.set()
            await asyncio.sleep(STALL_LINK_S / SCALE)  # wall s: the emulated link runs at SCALE of wall time
            held = m.status()
            assert held.state == "on" and not held.fault, held  # no fault: the drives hold
            assert realframe.frame(live)["power"]["quiet"] is True  # an agent sees the quiet host live, with no console
            health = [h for _, h in m.link.health()]
            assert health and health[-1].quiet is not None and health[-1].quiet[2] == 1, health[-1:]  # the board says host_quiet
            quiet.clear()
            await until(lambda: m.link.health()[-1][1].quiet[2] == 0, 60)  # it noticed the host back by itself
            await until(lambda: live.started_by is None, 240)  # the Move ran to its end
            st = m.status()
            assert st.state == "on" and not st.fault, st
            last = m.link.health()[-1][1].quiet
            assert last[0] == 1 and last[1] == 0 and last[3] >= 300, last  # one stall, none released, the longest it came back from
            assert (realscripts.home_offset(live.session) or 0.0) > 0.3  # and it stands at the target, away from home
            await a.close()

    run(go(), 400)


def test_a_host_silent_past_the_release_time_says_why_the_machine_is_off_until_an_enable(monkeypatch):
    """#945: past T_release the G474 lets the drives go: the machine is `off`, and what an agent reads (the frame, readiness, the text a Move ends with) names the
    cause, the limit and the way back, until the next Enable."""
    quiet, send = threading.Event(), RealMachine.send
    monkeypatch.setattr(RealMachine, "send", lambda self, q, t=None: None if quiet.is_set() else send(self, q, t))

    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            a = await c.ws_connect("/ws")
            me = (await next_msg(a, "hello"))["you"]
            await a.send_str(json.dumps({"type": "claim"}))
            await until(lambda: hub.lease.holder == me)
            await enable_on(a, live, 60)
            assert realframe.frame(live)["power"]["why"] is None
            quiet.set()
            await until(lambda: live.session.status().state == "off", 3 * (silence.RELEASE_S + 2) / SCALE)
            await until(lambda: live.session.machine.host_silence().released, 30)  # (the next HEALTH, 10 Hz of link time)
            why = realframe.frame(live)["power"]["why"]
            assert why and why.startswith("released: host silent") and "Enable" in why and f"{silence.RELEASE_S:.2f} s" in why, why
            assert why in [m["why"] for m in modegate.missing(modegate.snapshot(cast(Any, live)), "balance")][0]  # readiness says it (first: the power refusal)
            assert why in (realhold.broken(live.session, None, True) or "")  # and so does the text a motion ends with
            quiet.clear()
            await enable_on(a, live, 60)  # a plain Enable is the way out
            await until(lambda: realframe.frame(live)["power"]["why"] is None, 30)
            await a.close()

    run(go(), 600)
