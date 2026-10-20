"""The user's Pause (host/gate.py, host/clock.py park, host/live.py command): the session thread
parks (no simulated time, no frames, ~0 CPU), the state stays exactly as it was, Resume
continues from it; a page joining while paused gets the frame it parked on."""

import asyncio
import json
import threading
import time

import numpy as np
from aiohttp.test_utils import TestClient, TestServer

from host.clock import park
from host.gate import Gate
from host.live import Live
from host.server import SESSION, make_app


def test_the_gate_opens_only_when_watched_and_not_paused_and_close_opens_it():
    g = Gate(watched=False)
    assert not g.open
    g.watch(True)
    assert g.open
    g.pause(True)
    assert not g.open
    g.watch(False)
    g.pause(False)
    assert not g.open  # nobody watching
    woke = threading.Event()
    t = threading.Thread(target=lambda: (g.hold(), woke.set()))
    t.start()
    assert not woke.wait(0.1)  # a walk parks while it is shut
    g.close()
    assert woke.wait(1) and g.open


def test_a_resume_and_pause_while_parking_is_seen_and_said_again():
    """park works (commands, a frame) before it waits: a Resume and a Pause meanwhile are not missed."""
    class Fake:
        def __init__(self):
            self.gate, self.keep, self.still, self.out = Gate(), None, None, []
            self._stop, self.n = threading.Event(), 0
            self.gate.pause(True)

        def _commands(self):
            self.n += 1
            if self.n == 1:  # while it works: another page resumes, and pauses again
                self.gate.pause(False)
                self.gate.pause(True)

        def _frame(self):
            return {"type": "frame", "n": self.n, "sim": {"paused": self.gate.paused}}

        def emit(self, m):
            self.out.append(m)
    f = Fake()
    t = threading.Thread(target=park, args=(f,))
    t.start()
    assert _until(lambda: len(f.out) == 2, 5)  # it looked again: said so again
    time.sleep(0.1)
    assert t.is_alive() and len(f.out) == 2 and f.still is f.out[-1]  # and waits, without waking
    f.gate.pause(False)
    t.join(2)
    assert not t.is_alive() and f.still is None


def _until(cond, timeout=30.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


def test_pause_parks_the_thread_keeps_the_state_and_resume_continues(rig_json):
    out = []
    live = Live(rig_json, out.append, powered=True, seed=3)
    live.start()
    try:
        assert _until(lambda: any(m["type"] == "frame" for m in out) and live.plant.t > 0.05)
        live.command({"type": "sim", "action": "pause", "on": True}, page=1)
        assert _until(lambda: live.still is not None)
        frames = [m for m in out if m["type"] == "frame"]
        assert frames[-1]["sim"]["paused"] and frames[-1] is live.still  # the last frame says so
        t, q, n = live.plant.t, live.plant.d.qpos.copy(), len(out)
        time.sleep(0.5)  # parked: nothing advances (process CPU time is not evidence: any leaked thread counts, audit A69)
        assert live.plant.t == t and np.array_equal(live.plant.d.qpos, q) and len(out) == n
        assert live.hello()["sim"]["paused"]

        live.command({"type": "mode", "mode": "move"}, page=1)  # refused at once: nothing runs to act on it
        assert out[-1] == {"type": "refused", "to": 1, "re": "mode", "message": "the simulation is paused: Resume first"}
        live.command({"type": "sim", "action": "drop"}, page=1)
        assert out[-1]["re"] == "sim" and out[-1]["action"] == "drop"  # refused, by its action
        live.command({"type": "sim", "action": "timescale", "k": 0.5}, page=1)  # taken, applied on Resume
        live.command({"type": "power", "action": "stop"}, page=1)  # Stop is taken too
        assert live.inbox.qsize() == 2
        live.command({"type": "sim", "action": "pause", "on": "yes"}, page=1)
        assert out[-1]["type"] == "refused" and out[-1]["re"] == "sim"

        live.command({"type": "sim", "action": "pause", "on": False}, page=1)
        assert _until(lambda: live.plant.t > t + 0.02)
        after = [m for m in out[n:] if m["type"] == "frame"]
        assert after and not after[-1]["sim"]["paused"] and after[-1]["sim"]["k"] == 0.5
        assert after[-1]["host"]["power"]["state"] != "on"  # the Stop taken while paused acted
        assert min(f["sim"]["t"] for f in after) >= t  # it continued from where it stood
        assert live.still is None
    finally:
        live.stop()


def test_a_page_joining_a_paused_session_gets_the_frame_it_parked_on():
    async def go():
        app = make_app(prewarm=True)
        async with TestClient(TestServer(app)) as c:
            ws = await c.ws_connect("/ws")
            assert json.loads((await ws.receive(timeout=60)).data)["type"] == "hello"
            while json.loads((await ws.receive(timeout=10)).data)["type"] != "frame":
                pass
            await ws.send_str(json.dumps({"type": "sim", "action": "pause", "on": True}))
            async def paused():
                while not ((m := json.loads((await ws.receive()).data))["type"] == "frame" and m["sim"]["paused"]):
                    pass
            await asyncio.wait_for(paused(), 10)  # a deadline: a missing paused frame fails, not hangs
            live = app[SESSION].live
            assert live is not None
            await ws.close()
            for _ in range(50):
                if not live.gate.watched:
                    break
                await asyncio.sleep(0.05)
            ws = await c.ws_connect("/ws")  # a reload while paused
            hello = json.loads((await ws.receive(timeout=10)).data)
            still = json.loads((await ws.receive(timeout=10)).data)
            assert hello["sim"]["paused"] and still["type"] == "frame" and still["sim"]["paused"]
            assert still["sim"]["t"] == live.plant.t  # the machine as it stands
            await ws.close()
    asyncio.run(go())
