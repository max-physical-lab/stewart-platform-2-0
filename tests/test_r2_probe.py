"""Reader 2's probes of the check stroke (#341), on a throwaway branch: what a client, a page's Calibrate and an older client meet. Prints `R2 ...` lines."""

import asyncio
import json
import time
from types import SimpleNamespace

import numpy as np
import pytest

from host.base import fwcfg
from host.cal import zerogate  # noqa: F401
from host.session import holding, machsel
from host.served.realsession import Session
from tests.emufix import SCALE, powered, wait_booted
from tests.realws import claimed_ws, emu_server, fresh, frame_where, next_msg, pumping, run, until
from tests.test_fault_matrix_emu import client, follow_next, healthy, seen, settled, status

LEG = 4
TRIES = int(fwcfg.const("PROVE_TRIES"))


def said(tag, x):
    print(f"R2 {tag} " + json.dumps(x, ensure_ascii=False, default=str), flush=True)


@pytest.mark.parametrize("n", [0, 1, 2, 3, 4])
@pytest.mark.parametrize("leg", [1, 4])
def test_how_long(n, leg):
    s = Session.open(machsel.parse("emu"), scale=SCALE, emu=powered({"seed": 3 + leg}), prepare=False)
    try:
        wait_booted(s)
        if n:
            s.emulator.command(f"fault {leg} one_phase {n}")
        t0 = s.clock.now()
        s.drive_power("enable")
        s.wait("enabling", 2.0)
        s.wait(("on", "fault"), 20.0)
        st = s.status()
        said("LONG", {"leg": leg, "n": n, "link_s": round(s.clock.now() - t0, 2), "state": st.state, "fault": st.fault})
    finally:
        s.close()


async def _on(port, clock):
    first = await settled(port, clock, 60.0, lambda s: "power enable" in s["next"])
    s, ran = await follow_next(port, clock, first)
    assert healthy(s), (seen(s), ran)


@pytest.mark.parametrize("n", [4, 9, 999])
def test_the_cli_out_of_the_stroke_fault(n):
    """A leg whose drive comes up wrong n times: what the CLI says, and where the commands it names lead."""

    async def go():
        async with emu_server(scale=1.0) as (c, _hub, live):
            port, clock = c.port, live.session.clock
            await _on(port, clock)
            doc = await client(port, "power release")
            await settled(port, clock, 5.0, lambda s: s["power"] == "off")
            live.session.emulator.command(f"fault {LEG} one_phase {n}")
            t = time.monotonic()
            doc = await client(port, "power enable")
            said("CLI", {"n": n, "wall": round(time.monotonic() - t, 1), "doc": {k: doc[k] for k in doc if k != "state"}, "state": seen(doc.get("state") or {})})
            s = await status(port)
            said("STATUS", {"n": n, "s": seen(s), "park": s.get("park")})
            s, ran = await follow_next(port, clock, s)
            said("BACK", {"n": n, "ran": ran, "healthy": healthy(s), "end": seen(s)})
            return healthy(s)

    ok = run(go(), 280)
    assert ok or n == 999


def _hub_calibrate(tmp_path, monkeypatch, fault: str):
    from tests.test_recalibrate import DOUBT, HOME, Camera, trusted, turns

    monkeypatch.setattr(holding, "record_path", lambda: tmp_path / holding.FILE)

    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            pumping(c)
            ws, _ = await claimed_ws(c, hub)
            s = live.session
            m, home = s.machine, s.ready()[0].home

            class Seen(Camera):
                def __getattr__(self, name):
                    return getattr(real, name)

                def recovery_evidence(self, epoch, max_age_s):
                    return None

                def recovery_deadline(self, epoch, max_age_s):
                    return time.monotonic() + max_age_s

            real, w = live.vision, SimpleNamespace(machine=m, pose=None)
            cam = Seen(w, [])

            def at_pose(world, machine):
                w.pose = s.host.measured()
                w.pose = HOME if np.linalg.norm(w.pose - home) < 3 else w.pose
                return trusted(world, machine)

            cam.looks = [turns, at_pose]
            monkeypatch.setattr(live, "vision", cam)
            await ws.send_str(json.dumps({"type": "power", "action": "enable"}))
            await until(lambda: s.status().state == "on" and s.host.power == "on", 60)
            await asyncio.sleep(0.5)
            if fault == "stroke":
                await ws.send_str(json.dumps({"type": "power", "action": "release"}))
                await until(lambda: s.status().state == "off", 60)
                await asyncio.sleep(0.5)
                s.emulator.command(f"fault {LEG} one_phase {1 + TRIES}")
                await ws.send_str(json.dumps({"type": "power", "action": "enable"}))
            else:
                await asyncio.sleep(0.5)
                s.emulator.command(f"fault {LEG} frozen_f5")
                to = np.array(home, float)
                to[2] += 3.0
                await ws.send_str(json.dumps({"type": "move", "target": to.tolist(), "speed": 0.3}))
                said("PLANNED", {k: v for k, v in (await next_msg(ws, "planned", 60, answers="move")).items() if k in ("T", "to")})
            await until(lambda: s.status().state == "fault", 90)
            said("FAULT", {"fault": s.status().fault})
            s.emulator.command(f"fault {LEG} frozen_f5 off")
            await asyncio.sleep(2.0)
            m.zeros_unverified, m.turns_proven = DOUBT, False
            since = time.perf_counter()
            await ws.send_str(json.dumps({"type": "calrun", "action": "recalibrate"}))
            await until(lambda: live.recal.running, 30)
            track, last = [], None
            t0 = s.clock.now()

            async def watch():
                nonlocal last
                while True:
                    st = s.status()
                    now = (st.state, tuple(st.drives), st.fault)
                    if now != last:
                        last = now
                        track.append((round(s.clock.now() - t0, 3), st.state, "".join(d[0:2] + " " for d in st.drives), (st.fault or "")[:80]))
                    await asyncio.sleep(0.002)

            seer = asyncio.ensure_future(watch())
            f = await frame_where(ws, lambda f: fresh(f, since) and f["host"]["recalibrate"]["result"] is not None, 200)
            seer.cancel()
            got = f["host"]["recalibrate"]
            said("RECAL", {"fault": fault, "result": got["result"], "state": s.status().state, "track": track[:14]})
            return bool(got["result"]["ok"])

    return run(go(), 280)


@pytest.mark.usefixtures("patient_emulator")
@pytest.mark.parametrize("fault,k", [(f, k) for f in ("frozen", "stroke") for k in range(3)])
def test_calibrate_out_of_a_follow_fault(tmp_path, monkeypatch, fault, k):
    assert _hub_calibrate(tmp_path, monkeypatch, fault)


def test_an_older_client(monkeypatch):
    """The client of main waits 5 s for `on`: what it says when legs are enabled again on the way."""
    from host.client import api

    monkeypatch.setitem(api.POWER_WAIT, "enable", 5.0)

    async def go():
        async with emu_server(scale=1.0) as (c, _hub, live):
            port, clock = c.port, live.session.clock
            await _on(port, clock)
            for n in (1, 3):
                await client(port, "power release")
                await settled(port, clock, 5.0, lambda s: s["power"] == "off")
                live.session.emulator.command(f"fault {LEG} one_phase {n}")
                t = time.monotonic()
                doc = await client(port, "power enable")
                said("OLD", {"n": n, "wall": round(time.monotonic() - t, 1), "doc": {k: doc[k] for k in doc if k != "state"}, "power": (doc.get("state") or {}).get("power")})
                await settled(port, clock, 20.0)

    run(go(), 280)


def test_the_h5_dry_run_moves_home(tmp_path):
    """ident/step_can.py record_h5: Enable, 0.2 s, a move to home, the angles there; release; the angles on the blocks."""
    from host.cal.calfile import CalFile
    from ident import step_can
    from ident.ctx import Ctx

    c = Ctx(tmp_path, "sim", CalFile(tmp_path / "calibration.json", "sim"), SimpleNamespace(seed=0, world=SimpleNamespace(zero=None)))
    step_can.record_h5(c)
    d = json.loads(c.path("h5.json").read_text())
    home, land = np.array(d["home_deg"]), np.array(d["landing_deg"])
    want = np.degrees(c.ik.solve(step_can_home(), np.zeros(6)))
    o = step_can.analyse_h5(c)
    said("H5", {"home_from_the_angles_of_home": np.abs(home - want).max(1).round(2).tolist(), "fell": round(float(np.abs(land - home).max(1).mean()), 2),
                "ok": o.ok, "failed": [k.name for k in o.checks if not k.ok]})
    assert np.abs(home - want).max() < 5.0


def step_can_home():
    from host.cal.calibrate import HOME

    return HOME
