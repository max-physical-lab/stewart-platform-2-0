"""The playground's exact messages (tests/fixtures/playground_msgs.json; the page's builders make them: tests/control_power.test.mjs)
on the emulated hub, from a GUI connection (`?role=gui` with the server's own Origin, as a browser sends it): each takes effect or is
refused as the host says, the hello says EMU, a release does what frame.power_can said it would, and claim.take is a person's."""

import json
import time
from pathlib import Path

import numpy as np

from hwc.serve.machine.modes import Hold
from tests.poses import HOME

from tests.realws import RESTED_S, emu_server, frame_where, fresh, next_msg, rested, run, until

STEPS = json.loads((Path(__file__).parent / "fixtures" / "playground_msgs.json").read_text())["steps"]


async def _gui(c):
    """A page as a browser opens it: /ws?role=gui, Origin this server."""
    ws = await c.ws_connect("/ws?progress=1&role=gui", headers={"Origin": f"http://{c.server.host}:{c.server.port}"})
    return ws, await next_msg(ws, "hello", 120)


def _target(step) -> list:
    return (
        [float(x) for x in HOME[:6]]
        if step["dz"] == 0
        else [*map(float, HOME[:2]), float(HOME[2]) + step["dz"], *map(float, HOME[3:6])]
    )


def _setpoint_stands(s):
    """Whether the setpoint has stood for RESTED_S, for `until`: a move can end in a brake of a few ms, and a move certified from a setpoint
    that still goes on is refused ("the machine moved while it was certified")."""
    since, at = s.clock.now(), s.host.setpoint

    def stands() -> bool:
        nonlocal since, at
        if not np.array_equal(s.host.setpoint, at):
            since, at = s.clock.now(), s.host.setpoint
        return s.clock.now() - since >= RESTED_S

    return stands


async def _then(ws, live, hub, me, step, can):
    then, s = step["then"], live.session
    if then == "claimed":
        await until(lambda: hub.lease.holder == me)
    elif then == "on":
        await until(lambda: s.status().state == "on", 30)
    elif then == "planned_dry":
        assert (await next_msg(ws, "planned", timeout=90))["dry"] is True
    elif then == "held_there":
        assert (await next_msg(ws, "planned", timeout=90))["dry"] is False
        await until(lambda: isinstance(s.host.mode, Hold) and live.started_by is None, 120)
        assert abs(s.host.setpoint[2] - _target(step)[2]) < 0.05
        await until(_setpoint_stands(s), 30)
    elif then.startswith("refused:"):
        assert then[8:] in (await next_msg(ws, "refused", re=step["msg"]["type"]))["message"]
    elif then == "stopped":
        await until(lambda: s.status().state == "stopped", 30)
    elif (
        then == "as_power_can"
    ):  # the page showed Release as the host said: it is taken, or refused with that code's words
        if can is None:  # (read through the frames: a refusal that comes instead is named, not a bare timeout)
            await frame_where(ws, lambda m: s.status().state == "off", 30)
        else:
            assert (await next_msg(ws, "refused", re="power"))["message"]
    else:
        raise AssertionError(then)


def test_the_playgrounds_messages_on_the_emulated_hub():
    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            ws, hello = await _gui(c)
            assert hello["kind"] == "emu" and hello["machineInfo"]["kind"] == "emu"
            assert {(v["type"], v["action"]) for v in hello["verbs"]} >= {
                ("claim", None),
                ("claim", "take"),
                ("power", "release"),
            }
            for step in STEPS:
                if step["then"] == "on":
                    await frame_where(ws, rested())
                msg = dict(step["msg"])
                if "dz" in step:
                    msg["target"] = _target(step)
                now = time.perf_counter()
                asks = (
                    step["then"] == "as_power_can"
                )  # sent once the plate has settled: "moving" after a Stop ends by itself
                can = (
                    await frame_where(
                        ws,
                        lambda m, now=now, asks=asks: (
                            fresh(m, now) and not (asks and m["power_can"]["release"] == "moving")
                        ),
                    )
                )["power_can"]["release"]  # the machine now, not a queued frame
                await ws.send_str(json.dumps(msg))
                await _then(ws, live, hub, hello["you"], step, can)
            await ws.close()

    run(go(), 400)


def test_a_person_takes_the_lease_an_agent_cannot():
    async def go():
        async with emu_server() as (c, hub, _live):
            agent = await c.ws_connect("/ws")  # host.client's way: no role, no Origin
            ya = (await next_msg(agent, "hello", 120))["you"]
            await agent.send_str(json.dumps({"type": "claim", "who": "bench"}))
            await until(lambda: hub.lease.holder == ya)
            gui, hello = await _gui(c)
            f = await next_msg(gui, "frame")
            assert f["lease"]["holder"] == ya and f["lease"]["who"] == "bench"
            assert f["machine"] == {
                "kind": "emu",
                "link": "connected",
                "why": None,
                "device": None,
                "sn": None,
            }  # the pill's
            await gui.send_str(json.dumps({"type": "power", "action": "enable"}))
            assert (
                f"(#{ya}) has control" in (await next_msg(gui, "refused", re="power"))["message"]
            )  # hwc's words (hwc.serve.control.lease)
            await agent.send_str(json.dumps({"type": "claim", "action": "take"}))
            assert (await next_msg(agent, "refused", re="claim")).get("code") == "take_gui_only"
            await gui.send_str(json.dumps({"type": "claim", "action": "take", "who": "playground"}))
            await until(lambda: hub.lease.holder == hello["you"])
            await agent.send_str(
                json.dumps({"type": "claim"})
            )  # live: the person's now, the agent waits for it to lapse
            assert "has control" in (await next_msg(agent, "refused", re="claim"))["message"]
            await agent.close()
            await gui.close()

    run(go(), 200)
