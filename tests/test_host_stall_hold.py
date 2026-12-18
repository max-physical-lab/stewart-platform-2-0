"""#945: a stall of the hub is a hold, not a fault. The hub (Python, on a shared laptop) stands still for 400 ms (link time) in the middle of a Move: the G474 holds
at the measured pose (host_quiet in its HEALTH) and nothing faults. SC3 (#1199): the hub coming back does not resume the old Move; it is abandoned, the run ends
and says why, and only a new motion (its MOTION) ends the hold. The stall is `RealMachine.send` doing nothing (what a tick that did not run, or a `send` that
refused a stale STATUS, both are to the board: no TARGET)."""

import asyncio
import json
import threading

import numpy as np

from host.machine.realmachine import RealMachine
from host.served import realframe, realscripts
from tests.realws import SCALE, emu_server, enable_on, next_msg, run, until

STALL_LINK_S = 0.4  # past the old 250 ms fault (a stall of any length is a hold: #953)
RELEASE_LINK_S = 5.8  # the old timed release (#945), which no longer exists


def test_a_400_ms_stall_in_the_middle_of_a_move_is_a_hold_that_abandons_the_move_until_a_new_motion(monkeypatch):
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
            await until(lambda: live.started_by is None, 60)  # the Move is abandoned: the run ends, and says why
            await asyncio.sleep(STALL_LINK_S / SCALE)  # the hub is back and ticking: the old Move does not resume
            st = m.status()
            assert st.state == "on" and not st.fault, st
            assert np.abs(st.q - held.q).max() < 0.05, (
                st.q,
                held.q,
            )  # still where it held, not on its way to the target
            assert (
                m.link.health()[-1][1].quiet[1] == 1 and m.lost is None
            )  # the hold stands, and the link is up (no deafness)
            assert any("abandoned" in (e.get("why") or "") for e in live.session.log.events("watchdog_hold"))
            await a.send_str(json.dumps({"type": "move", "target": target.tolist(), "speed": 0.2}))  # a new motion
            await until(lambda: m.link.health()[-1][1].quiet[1] == 0, 60)  # its MOTION ended the hold
            await until(lambda: live.started_by is not None, 60)
            await until(lambda: live.started_by is None, 240)  # and the new Move ran to its end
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
    (the frame's power.quiet and power.why) says what it is doing and what ends it. SC3 (#1199): the host coming back does not clear them; a new motion does."""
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
            await asyncio.sleep(RELEASE_LINK_S / SCALE)  # the host is back and ticking
            power = realframe.frame(live)["host"]["power"]
            assert power["quiet"] is True and "new motion" in (power["why"] or ""), (
                power
            )  # the hold stands, and says what ends it
            assert m.lost is None and m.status().state == "on"
            target = np.asarray(live.session.ready()[0].home, float) + np.array(
                [0, 0, 6.0, 0, 0, 0]
            )  # (mm: well away from where it holds)
            await a.send_str(json.dumps({"type": "move", "target": target.tolist(), "speed": 0.2}))  # a new motion
            await until(
                lambda: realframe.frame(live)["host"]["power"]["why"] is None, 60
            )  # its MOTION ended the hold: both clear
            assert m.status().state == "on"
            await a.close()

    run(go(), 600)
