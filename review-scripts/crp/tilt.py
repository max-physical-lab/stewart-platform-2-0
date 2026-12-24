"""What the plate and the ball do when the camera of a ball trial stops, on the emulator: the balance server, its a ball put 70 mm off the centre
during the trial, the camera cut `AT` s after it first saw the ball, while the law brings it in.
    python review-scripts/crp/tilt.py CASE AT        CASE: raises (a closed socket) | silent (no frame for 0.5 s, then the fault) | quiet (no frame for 5 s,
                                                     then the fault: camd alive, its camera not)
Prints the plate's commanded tilt, the mode and the ball's true place (its camera read past the hub) at times after the last frame."""

import asyncio
import json
import os
import sys
import tempfile
import threading
import time

import numpy as np

os.environ.setdefault("SP2_STATE_DIR", tempfile.mkdtemp())

from tests.realws import emu_server, run, until
from tests.test_real_modes_emu import _enabled

DEAD = {"raises": 0.0, "silent": 0.5, "quiet": 5.0}


async def go(case: str, at: float) -> None:
    async with emu_server(booted=True, camera="emu") as (c, hub, live):
        live.stage_max = "S2"
        a = await _enabled(c, hub, live)
        await until(lambda: live.session.report()["camera"]["state"] == "live", 60)
        await a.send_str(json.dumps({"type": "mode", "mode": "balance", "secs": 20}))
        await until(lambda: live.trials.trial is not None, 120)
        s, trial = live.session, live.trials.trial
        sensor, rows, places, cut, ball = s.runner.sensor, [], [], {}, {}
        read = sensor.sensor.update
        cam, radius = sensor.cam, sensor.radius

        def place(frames) -> None:
            for f in frames:
                R, x, _ = s.host.belief(f.t)  # (three values since calm-ball: two raised in here, taken for a broken camera)
                xy = None if f.px is None else np.round(cam.backproject(f.px, R, x, radius)[:2], 1).tolist()
                places.append((f.t, xy))

        def update():
            got = read()
            place(got)
            if not ball and (saw := [f.t for f in got if f.px is not None]):
                ball["t"] = saw[0]
            if not ball or s.host.t < ball["t"] + at:
                if got:
                    cut["t"] = got[-1].t
                return got
            if s.host.t - cut["t"] >= DEAD[case]:
                raise OSError("camera unplugged")
            return []

        sensor.sensor.update = update
        await a.send_str(json.dumps({"type": "sim", "action": "drop", "xy": [70, 0], "height": 0, "v": [0, 0]}))
        await until(lambda: ball, 60)
        done = threading.Event()

        def sample():
            while not done.is_set():
                h = s.host
                sp = np.asarray(h.setpoint, float)
                rows.append((h.t, float(np.hypot(sp[3], sp[4])), type(h.mode).__name__, sensor.fault is not None, live.trials.trial is None))
                if sensor.fault is not None:  # (the tick reads a broken camera no more: read on past it)
                    place(read())
                time.sleep(0.002)

        t = threading.Thread(target=sample)
        t.start()
        await until(lambda: s.host.t > ball["t"] + at + DEAD[case] + 3.0, 200)
        done.set()
        t.join()
        t0 = cut["t"]
        first = lambda k: next((round((r[0] - t0) * 1e3) for r in rows if r[0] >= t0 and r[k]), None)
        held = next((round((r[0] - t0) * 1e3) for r in rows if r[0] > t0 and r[2] in ("Hold", "Brake")), None)
        print(f"== {case}, lost {at} s after it saw the ball, {cut["t"] - trial.t0:.1f} s into the trial: ms after the last frame: fault {first(3)}, mode stopped {held}, trial over {first(4)}")
        for dt in (0.0, 0.1, 0.3, 0.45, 0.5, 0.55, 0.6, 1.0, 1.5, 2.0, 3.0, 4.0, 5.0, 6.0):
            r = next((r for r in rows if r[0] >= t0 + dt), None)
            p = next((p for t, p in places if t >= t0 + dt), None)
            if r is not None:
                print(f"   +{dt:4.2f} s: tilt commanded {r[1]:5.2f} deg, mode {r[2]:8s} ball at {p} mm from the centre {None if p is None else round(float(np.hypot(*p)))}", flush=True)
        await a.close()
    await asyncio.sleep(0)


run(go(sys.argv[1], float(sys.argv[2])), 280)
