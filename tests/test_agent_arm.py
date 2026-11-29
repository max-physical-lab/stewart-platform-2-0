"""agentArm (host/agentarm.py, 13 §A5): an agent connection's agent_arm verbs on a gated hub wait for the user's arming from the
playground; Stop never does; a GUI never does; an arming lapses; only a GUI with this server's Origin arms. Pure (a fake live: the
gate, the roles, expiry) and on an emulated hub built with the gate (make_app(machine=emu, agent_arm=True))."""

import json
from types import SimpleNamespace

from hwc.serve.lease import Lease

from host import agentarm, leasing, machsel, realcmd
from host.server import make_app
from tests.realws import SCALE, _served, next_msg, run, until


def _req(role=None, origin=True):
    return SimpleNamespace(headers={"Origin": "http://h:1"} if origin else {}, host="h:1", query={"role": role} if role else {})


class _Live(SimpleNamespace):  # (weak-referable and hashable by identity: agentarm keys its state by the live session)
    def __hash__(self) -> int:
        return id(self)


def _live(on=True):
    lease, out = Lease(), []
    live = _Live(lease=lease, spec=SimpleNamespace(kind="emu"), rig_kind="platform", _out=out.append, absent=False,
                           session=SimpleNamespace(log=SimpleNamespace(add=lambda kind, **kw: out.append({"log": kind, **kw}))))
    leasing.on_page(lease)(1, _req())  # an agent: no role
    leasing.on_page(lease)(2, _req("gui"))  # a person's page
    leasing.on_page(lease)(3, _req("gui", origin=False))  # says gui, sends no Origin: an agent
    agentarm.gate(live, on)
    return live, out


ENABLE, STOP = {"type": "power", "action": "enable"}, {"type": "power", "action": "stop"}


def test_an_unarmed_agent_is_refused_its_drive_verbs_not_stop_and_not_a_person(monkeypatch):
    live, out = _live()
    assert realcmd.admit(live, ENABLE, 1) is False and out[-1]["message"].startswith("agent_not_armed")
    assert realcmd.admit(live, {"type": "claim"}, 1) is False  # claim needs arming too (its row: agent_arm)
    assert realcmd.admit(live, STOP, 1) is True and realcmd.admit(live, {"type": "stopScript"}, 1) is True
    assert realcmd.admit(live, ENABLE, 2) is True  # the GUI
    assert realcmd.admit(live, ENABLE, 3) is False  # role=gui without the Origin: an agent
    assert agentarm.frame(live) == {"until": None, "by": None, "left": 0.0}


def test_a_person_arms_it_for_minutes_then_it_lapses(monkeypatch):
    live, out = _live()
    now = [1000.0]
    monkeypatch.setattr(agentarm.time, "time", lambda: now[0])
    assert realcmd.admit(live, {"type": "agent", "action": "arm", "minutes": 1}, 1) is False  # an agent cannot arm
    assert "arm_gui_only" in out[-1]["message"]
    assert realcmd.admit(live, {"type": "agent", "action": "arm", "minutes": 1}, 3) is False  # nor a gui without the Origin
    for bad in (0, 31, 2.5, True, None):
        assert realcmd.admit(live, {"type": "agent", "action": "arm", "minutes": bad}, 2) is False
    assert realcmd.admit(live, {"type": "agent", "action": "arm", "minutes": 1}, 2) == "acted"
    assert {"log": "agentArm", "event": "armed", "minutes": 1, "by": "page #2", "page": 2} in out
    assert realcmd.admit(live, ENABLE, 1) is True
    now[0] += 61
    assert realcmd.admit(live, ENABLE, 1) is False and out[-1]["message"].startswith("agent_not_armed")
    assert [e for e in out if e.get("event") == "expired"] == [{"log": "agentArm", "event": "expired", "by": "page #2"}]


def test_no_gate_no_refusal():
    live, _out = _live(on=False)
    assert realcmd.admit(live, ENABLE, 1) is True and agentarm.frame(live) is None
    assert realcmd.admit(live, {"type": "agent", "action": "arm", "minutes": 5}, 2) is False  # no gate to arm


def test_the_emulated_hub_with_the_gate():
    async def go():
        app = make_app(prewarm=True, machine=machsel.parse("emu"), scale=SCALE, agent_arm=True)
        async with _served(app) as (c, hub, _live):
            agent = await c.ws_connect("/ws")
            hello = await next_msg(agent, "hello", 120)
            assert hello["agentArm"] == {"until": None, "by": None, "left": 0.0}
            await agent.send_str(json.dumps(ENABLE))
            assert "agent_not_armed" in (await next_msg(agent, "refused", re="power"))["message"]
            await agent.send_str(json.dumps(STOP))  # every page's: no refusal (the machine is off: the host's own answer, not the gate's)
            gui = await c.ws_connect("/ws?role=gui", headers={"Origin": f"http://{c.server.host}:{c.server.port}"})
            await next_msg(gui, "hello", 120)
            await gui.send_str(json.dumps({"type": "agent", "action": "arm", "minutes": 1}))
            f = await next_msg(agent, "frame", has=None)
            await until(lambda: (agentarm.frame(hub.live) or {}).get("left", 0) > 0)
            await agent.send_str(json.dumps({"type": "claim", "who": "bench"}))
            await until(lambda: hub.lease.holder is not None)
            assert f["agentArm"] is not None
            await agent.close()
            await gui.close()
    run(go(), 200)
