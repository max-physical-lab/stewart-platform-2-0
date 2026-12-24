"""Proof only, never for main (#1968): the whole way back of a leg that fell silent while it turned, and the read step behind the whole-turn trip."""

import asyncio
import json
import math
import os
import re
import sys
import threading
import time
from collections import deque

import numpy as np

from host.base.rigdata import PARK_POSE
from host.cal.calibrate import HOME
from host.safety import powerview
from host.session import ready
from tests.realws import emu_server, run, until
from tests.test_fault_matrix_emu import client, follow_next, healthy, seen, settled, status

RULE, WHAT = os.environ["RULE"], os.environ["WHAT"]


def _old(enc):
    mag = np.abs(enc.qd)
    if (np.isfinite(enc.t) & ~np.isfinite(mag)).any():
        return math.inf
    mag = mag[np.isfinite(mag)]
    return float(mag.max()) if mag.size else None


def say(word, **kw):
    print(word, json.dumps(kw, default=str, ensure_ascii=False), file=sys.__stdout__, flush=True)


def deg(q):
    return np.round(np.degrees(np.asarray(q, float)), 2).tolist()


def jumps(tape):
    """Every step of 3 deg or more between two tape rows, per leg, with the rows around the first of 11.25 deg or more."""
    rows = list(tape)
    q = np.array([r.q_read for r in rows], float)
    d = np.abs(np.diff(q, axis=0))
    big = np.argwhere(d >= math.radians(3.0))
    say("STEPS", n=len(rows), steps=[(int(i), int(j), round(math.degrees(q[i + 1, j] - q[i, j]), 2)) for i, j in big[:12]])
    turn = np.argwhere(d >= math.radians(11.25))
    if len(turn):
        i = int(turn[0][0])
        for k in range(max(0, i - 4), min(len(rows), i + 5)):
            r = rows[k]
            say("ROW", k=k - i, link=round(r.link_s, 4), seq=r.status_seq, state=r.board_state, qok=bin(r.qok), q=deg(r.q_read), t=np.round(r.t_read, 4).tolist(), cmd=deg(r.q_cmd))


def test_way_back(monkeypatch):
    if RULE == "old":
        monkeypatch.setattr(powerview, "fastest_crank", _old)
        monkeypatch.setattr(ready, "fastest_crank", _old)

    async def go():
        async with emu_server(booted=True, scale=1.0) as (c, _hub, live):
            port, clock, s = c.port, live.session.clock, live.session
            first = await settled(port, clock, 60.0, lambda x: healthy(x) or "power enable" in x["next"])
            x, ran = await follow_next(port, clock, first)
            assert healthy(x), (seen(x), ran)
            await asyncio.sleep(3.0)
            tape, theirs = deque(maxlen=20000), s.machine.on_tape_cb

            def tap(samples):
                theirs(samples)
                tape.extend(samples)

            s.machine.on_tape_cb = tap
            if WHAT == "park":
                end, ok = s.host.ik.reach(np.asarray(PARK_POSE, float))
                move = asyncio.create_task(client(port, "park --speed 0.3"))
                q2 = lambda: s.host.enc.q[2] + s.calib.zero_error[2]  # noqa: E731
                await until(lambda: abs(q2() - end[2]) < math.radians(3.5) and abs(s.host.enc.qd[2]) > 0.03, 60)
            else:
                move = asyncio.create_task(client(port, f"move --target 0,0,{float(HOME[2]) + 8},0,0,0 --speed 0.3"))
                await until(lambda: abs(s.host.enc.qd[2]) > 0.1, 60)
            at = s.host.enc.q.copy()
            if WHAT != "control":
                s.emulator.command("fault 2 mute")
            say("CUT", q=deg(at), qd=np.round(s.host.enc.qd, 3).tolist(), board=s.machine.status().state)
            await asyncio.sleep(1.5)
            s.emulator.command("fault 2 mute off")
            m = await move
            say("MOVE", ok=m["ok"], error=m.get("error"))
            x = await status(port)
            say("FAULT", tripped=str(s.runner.tripped), **seen(x))
            jumps(tape)
            if WHAT in ("trace", "control"):
                return
            doc = await client(port, "power stop")
            await asyncio.sleep(3.0)
            x = await status(port)
            say("STOPPED", stop=doc["ok"], **seen(x), qd=np.round(s.host.enc.qd, 3).tolist(), qok=bin(s.machine.qok))
            if WHAT == "supply":
                for cmd in ("power motor off", "power motor on"):
                    doc = await client(port, cmd)
                    say("SUPPLY", cmd=cmd, ok=doc["ok"], error=doc.get("error"))
                    await asyncio.sleep(5.0)
                x = await settled(port, clock, 20.0, lambda x: healthy(x) or bool(x["next"]))
            x, ran = await follow_next(port, clock, x)
            say("BACK" if healthy(x) else "NOT BACK", rule=RULE, what=WHAT, ran=ran, end=seen(x), why=str(s.waiting), moved=deg(s.machine.status().q - at))
            if WHAT == "camera" and not healthy(x):
                found = re.search(r"leg 2 ambiguous: Δ([+-][0-9.]+) deg", str(s.machine.status().fault))
                assert found, s.machine.status().fault
                q = s.machine.status().q.copy()
                q[2] = at[2] + math.radians(float(found[1]))  # the G474's own residue on the turn the other legs' sink names
                pose = np.asarray(s.host.ik.forward(q + s.calib.zero_error), float)
                say("CAMERA", q=deg(q), pose=np.round(pose, 2).tolist())
                stop = threading.Event()

                def film():
                    while not stop.is_set():
                        s.host.camera.set(pose, s.host.t)
                        time.sleep(0.05)

                threading.Thread(target=film, daemon=True).start()
                x = await settled(port, clock, 30.0, lambda x: healthy(x) or not x.get("waiting"))
                say("SEEN", **seen(x))
                x, ran = await follow_next(port, clock, x)
                stop.set()
                say("BACK" if healthy(x) else "NOT BACK", rule=RULE, what="camera given", ran=ran, end=seen(x), why=str(s.waiting))
            if healthy(x):
                m = await client(port, "move --target home --speed 0.3")
                say("MOVES", ok=m["ok"], error=m.get("error"))

    run(go(), 900)
