import asyncio
import json
import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from host.base.refused import HOST_STALLED, Reason
from host.cal import imucal, prepfit, zerogate
from host.calrun import calreads
from host.session.scriptrun import ScriptRun
from tests.realws import claimed_ws, emu_server, fresh, frame_where, pumping, run, until
from tests.test_recalibrate import DOUBT, HOME, Camera, _imu_section, trusted, turns


def say(*a):
    p = Path(os.environ.get("OUT", "/tmp")) / "probe.txt"
    with p.open("a") as f:
        print(*a, file=f, flush=True)


async def job(monkeypatch, name, hook=None, rec_first=False):
    async with emu_server(booted=True) as (c, hub, live):
        pumping(c)
        ws, _ = await claimed_ws(c, hub)
        m = live.session.machine
        store = calreads.store(live.session)
        actor, sec = _imu_section()
        store.update(actor, "test section", lambda d: d.__setitem__(imucal.KEY, sec), create=True)
        home = live.session.ready()[0].home

        class Seen(Camera):
            def __getattr__(self, n):
                return getattr(real, n)

            def recovery_evidence(self, epoch, max_age_s):
                return None

            def recovery_deadline(self, epoch, max_age_s):
                return time.monotonic() + max_age_s

        real, w = live.vision, SimpleNamespace(machine=m, pose=None)
        cam = Seen(w, [])

        def at_pose(world, machine):
            w.pose = live.session.host.measured()
            w.pose = HOME if np.linalg.norm(w.pose - home) < 3 else w.pose
            return trusted(world, machine)

        cam.looks = [turns, at_pose]
        m.zeros_unverified, m.turns_proven = DOUBT, False
        monkeypatch.setattr(live, "vision", cam)
        if hook:
            hook(live)
        since = time.perf_counter()
        if rec_first:
            await ws.send_str(json.dumps({"type": "rec", "action": "start"}))
            await until(lambda: live.recs.session_rec is not None and not live.recs.session_rec.meta.get("auto"), 30)
        await ws.send_str(json.dumps({"type": "calrun", "action": "recalibrate"}))
        await until(lambda: live.recal.running, 30)
        f = await frame_where(
            ws, lambda f: fresh(f, since) and (f["host"]["recalibrate"] or {}).get("result") is not None, 240
        )
        s = store.read().get("imu") or {}
        r = f["host"]["recalibrate"]["result"]
        say(name, "result", r["code"], r["why"], "| stored:", s.get("level_source"), "| state", live.session.status().state)


def cut_at(at):
    def hook(live):
        def go():
            while True:
                mode = live.session.host.mode
                if isinstance(mode, ScriptRun) and mode.elapsed(0) >= at:
                    live.hold("probe: a guard's hold (slip guard / daemon dropped)")
                    say(" held at script second", round(mode.elapsed(0), 2))
                    return
                time.sleep(0.01)

        threading.Thread(target=go, daemon=True).start()

    return hook


def test_partial_13_5(monkeypatch):
    run(job(monkeypatch, "cut@13.5s", cut_at(13.5)), 300)


def test_stop_during_fit(monkeypatch):
    real = prepfit.fit

    def hook(live):
        def fit(*a):
            out = real(*a)
            live.recal.cancel("probe: ended during the fit")
            return out

        monkeypatch.setattr(prepfit, "fit", fit)

    run(job(monkeypatch, "end-during-fit", hook), 300)


def test_stall_at_level_start(monkeypatch):
    real = zerogate.drive_gate

    def hook(live):
        n = []

        def gate(lv, *a, **k):
            if lv.recal.step == "level" and not n:
                n.append(1)
                return Reason("the host stalled a moment ago (probe)", HOST_STALLED)
            return real(lv, *a, **k)

        monkeypatch.setattr(zerogate, "drive_gate", gate)

    run(job(monkeypatch, "one-stall-at-level-start", hook), 300)


def test_session_recording_on(monkeypatch):
    run(job(monkeypatch, "session-rec", rec_first=True), 300)


def test_session_recording_ended_midway(monkeypatch):
    def hook(live):
        def go():
            from host.served import realsessionrec

            while True:
                mode = live.session.host.mode
                if isinstance(mode, ScriptRun) and mode.elapsed(0) >= 13.5:
                    realsessionrec.finish(live, "ended")
                    say(" session rec ended at script second", round(mode.elapsed(0), 2))
                    return
                time.sleep(0.01)

        threading.Thread(target=go, daemon=True).start()

    run(job(monkeypatch, "session-rec-ended@13.5s", hook, rec_first=True), 300)
