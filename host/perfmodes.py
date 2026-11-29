"""The live session's speed in each mode (the user's target: 2–3× real time in
every one): `SP2_LOCAL=1 sh tools/rtf.sh uv run python -m host.perfmodes [mode …]
[--seconds s] [--profile] [--inline]`. Each mode from a fresh powered session (host/perf.py SEED),
driven as the session thread drives it flat out (host/clock.py run: the
commands, a chunk of CHUNK simulated s, a frame every FRAME_EVERY chunks:
the chunk a 3× session takes, a frame each 1/60 s of its wall), warmed up
into the mode, then timed. rt = simulated s per CPU s of this process
(time.process_time: the session's own work; the wall gate's child process
left out). As the server builds it (`background`: the stream's walks and the ways out in their
own processes, off this one's clock), so the numbers are the twin's; their answers then come when
they come, so the end state is hashed (plant, drives, firmware) for --inline runs (walked here,
deterministic): a rewrite claimed to change nothing must leave every --inline digest as it was.
Streams: a page's slider target each frame (stream: 60 Hz of wall at 3×) or each chunk (stream60).
--profile: each mode under cProfile, its time by component (COMPONENTS: the
plant kernel's one call holds the drives, the pair gate and the locked F5
slots; host/perfsplit.py splits those).
"""

from __future__ import annotations

import cProfile
import hashlib
import json
import math
import pstats
import sys
import time

from balance.plant import ASSETS
from balance.stepper import Stepper

from .live import Live
from .perf import SEED
from .rate import RATE

CHUNK = 0.025  # simulated s per chunk (host/clock.py chunk at 3×: half a frame of wall)
FRAME_EVERY = 2  # chunks per frame (1/60 s of wall at 3×)
WARM = {"balance": 1.5, "catch": 1.5, "return": 1.5, "stream": 0.5, "stream60": 0.5, "script": 0.3, "disturb": 1.5,
        "hold": 0.3}


def _stream_pose(t: float) -> list:
    """A page's slider stream: x 15 mm and pitch 4° at 0.5 Hz."""
    s = math.sin(math.pi * t)
    return [15 * s, 0, 0, 0, 4 * s, 0]


def _enter(live: Live, mode: str) -> None:
    if mode in ("balance", "disturb"):  # with a ball on the plate (the session starts with it parked off the machine:
        live._apply({"type": "mode", "mode": "balance"})  # its contact is most of what Balance costs the kernel)
        live._apply({"type": "sim", "action": "place"})
    elif mode == "hold":
        live._apply({"type": "mode", "mode": "move"})
    elif mode == "stream60":
        live._apply({"type": "mode", "mode": "stream"})
    else:
        live._apply({"type": "mode", "mode": mode})


def _start(live: Live, mode: str) -> None:
    """What the timed window begins with."""
    if mode == "catch":
        live._apply({"type": "sim", "action": "drop", "xy": [30, -20], "height": 30, "v": [50, 0]})
    elif mode == "return":  # a throw from 1.85 m out, 0.8 s, struck back 1 m (host/returner.py; docs/process 342)
        live._apply({"type": "sim", "action": "throw", "aim": [0, 0], "height": 300, "azimuth": 0, "distance": 1850,
                     "time": 0.8})
    elif mode == "script":
        live._apply({"type": "script", "name": "sway"})
    elif mode == "disturb":
        live._apply({"type": "sim", "action": "disturb", "kind": "shake"})


def _drive(live: Live, mode: str, seconds: float, frames: list) -> None:
    end, n = live.plant.t + seconds, 0
    while live.plant.t < end - 1e-9:
        if mode.startswith("stream") and n % (1 if mode == "stream60" else FRAME_EVERY) == 0:  # a page's slider
            live._apply({"type": "stream", "target": _stream_pose(live.plant.t)})
        live._commands()
        live.runner.advance(min(live.plant.t + CHUNK, end))
        live._power()
        n += 1
        if n % FRAME_EVERY == 0:
            frames.append(live._frame())


def digest(live: Live) -> str:
    p, fw = live.plant, live.runner.machine.fw
    h = hashlib.sha256()
    for k in ("qpos", "qvel", "act", "qacc_warmstart"):
        h.update(getattr(p.d, k).tobytes())
    for dv in p.drives:
        h.update(repr((dv.enabled, dv.tripped, dv.theta, dv.omega, dv.zero_at, dv.delta, dv.servo.r,
                       dv.servo.target, dv.heard, dv.dropped)).encode())
    h.update(repr((fw.state, tuple(fw.drives), fw.fault, fw.wake, p.s)).encode())
    for a in (fw.q, fw.t_read, fw.target, p.load, live.host.setpoint):
        h.update(a.tobytes())
    return h.hexdigest()[:16]


class _KernelClock:
    """CPU s inside the plant kernel's calls (Stepper._call), the rest being the Python around it."""

    def __init__(self):
        self.s, self.n, self._call = 0.0, 0, Stepper._call
        clock = self

        def timed(stepper, args):
            t0 = time.process_time()
            clock._call(stepper, args)
            clock.s += time.process_time() - t0
            clock.n += 1
        setattr(Stepper, "_call", timed)  # noqa: B010 — the kernel call, swapped for the timed one

    def close(self) -> None:
        setattr(Stepper, "_call", self._call)  # noqa: B010 — a patch of a method, not a use of it


def measure(rig: dict, mode: str, seconds: float, prof: cProfile.Profile | None = None, inline: bool = False) -> dict:
    live = Live(rig, lambda m: None, powered=True, seed=SEED, background=not inline)
    kc = _KernelClock()
    try:
        frames: list = []
        _enter(live, mode)
        _drive(live, mode, WARM[mode], frames)
        _start(live, mode)
        frames.clear()
        kc.s = kc.n = 0
        t0, w0, s0 = time.process_time(), time.perf_counter(), live.plant.t
        if prof is not None:
            prof.enable()
        _drive(live, mode, seconds, frames)
        if prof is not None:
            prof.disable()
        cpu, wall, sim = time.process_time() - t0, time.perf_counter() - w0, live.plant.t - s0
        ticks = sim * RATE
        return {"mode": mode, "rt": sim / cpu, "rt_wall": sim / wall, "us_tick": cpu / ticks * 1e6,
                "kernel_us_tick": kc.s / ticks * 1e6, "calls_tick": kc.n / ticks,
                "digest": digest(live), "frames": len(frames), "host": live.mode}
    finally:
        kc.close()
        live.stop()


COMPONENTS = (  # (name, path fragments of the functions it holds), first match
    ("plant kernel", ("balance/stepper.py", "stepper.steps", "numba", "mujoco", "balance/plant.py", "balance/f5slots.py")),
    ("gate", ("balance/gate.py",)),
    ("firmware/G474", ("host/firmware.py", "host/fw", "host/usb.py", "balance/drive", "balance/bank.py", "balance/can.py")),
    ("runner", ("host/runner.py", "host/machine.py")),
    ("observer (camera, filter)", ("balance/sensor.py", "balance/camera.py", "balance/estimator.py", "balance/reads.py",
                                   "host/readout.py")),
    ("planner/policy", ("host/plan.py", "host/motion.py", "host/setpoint", "host/modes.py", "host/catch.py",
                        "host/returner.py", "returning/", "balance/control.py", "host/scripts.py", "host/host.py", "host/flight.py", "host/pitch.py")),
    ("safety/space", ("host/safety.py", "host/wallgate.py", "space/", "host/disturb.py", "host/response.py")),
    ("session (frames, commands)", ("host/report.py", "host/live.py", "host/commands.py", "host/clock.py",
                                    "hwc/serve/inbox.py", "host/certify.py", "json")),
)


def components(prof: cProfile.Profile) -> dict:
    st = pstats.Stats(prof)
    out: dict = {}
    for (file, _, fn), (_, _, tt, _, _) in st.stats.items():  # type: ignore[attr-defined]
        key = f"{file}:{fn}"
        name = next((c for c, frags in COMPONENTS if any(f in key for f in frags)), "other")
        out[name] = out.get(name, 0.0) + tt
    total = sum(out.values())
    return {k: v / total for k, v in sorted(out.items(), key=lambda kv: -kv[1])}


ENTRIES = (  # the session loop's entry points (host/runner.py, host/clock.py): cumulative, nested ones apart
    ("host/runner.py", "_idle"), ("host/machine.py", "pre_step"), ("host/machine.py", "post_step"),
    ("host/host.py", "tick"), ("host/usb.py", "pump"), ("host/usb.py", "read"), ("host/usb.py", "tick"),
    ("balance/sensor.py", "update"), ("host/runner.py", "<listcomp>"), ("host/live.py", "_frame"),
    ("host/live.py", "_commands"), ("host/live.py", "_power"), ("host/commands.py", "apply"),
)


def entries(prof: cProfile.Profile, ticks: float) -> dict:
    """µs a host tick (profiled) of each entry point, cumulative (callees in)."""
    st = pstats.Stats(prof)
    out = {}
    for (file, _, fn), (_, _, _, ct, _) in st.stats.items():  # type: ignore[attr-defined]
        for f, name in ENTRIES:
            if file.endswith(f) and fn == name:
                k = f"{f.split('/')[-1]}:{name}"
                out[k] = out.get(k, 0.0) + ct / ticks * 1e6
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


def top(prof: cProfile.Profile, n: int = 25) -> list:
    st = pstats.Stats(prof)
    rows = sorted(st.stats.items(), key=lambda kv: -kv[1][2])[:n]  # type: ignore[attr-defined]
    total = sum(v[2] for v in st.stats.values())  # type: ignore[attr-defined]
    return [(f"{f.split('stewart-platform-2-0')[-1]}:{ln} {fn}", v[1], round(100 * v[2] / total, 1))
            for (f, ln, fn), v in rows]


def main(argv: list) -> list:
    seconds, profile, inline = 3.0, "--profile" in argv, "--inline" in argv
    if "--seconds" in argv:
        seconds = float(argv[argv.index("--seconds") + 1])
    modes = [a for a in argv if a in WARM] or list(WARM)
    rig = json.loads((ASSETS / "rig.json").read_text())
    out = []
    for mode in modes:
        prof = cProfile.Profile() if profile else None
        r = measure(rig, mode, seconds, prof, inline)
        print(f"{mode:8s} rt {r['rt']:.2f} (wall {r['rt_wall']:.2f}) · {r['us_tick']:.0f} µs/tick: kernel "
              f"{r['kernel_us_tick']:.0f} ({r['calls_tick']:.1f} calls), Python {r['us_tick'] - r['kernel_us_tick']:.0f} · "
              f"digest {r['digest']} · {r['frames']} frames · host {r['host']}", flush=True)
        if prof is not None:
            r["components"], r["top"], r["entries"] = components(prof), top(prof), entries(prof, seconds * RATE)
            print("   " + ", ".join(f"{k} {100 * v:.0f} %" for k, v in r["components"].items()))
            print("   µs/tick profiled: " + ", ".join(f"{k} {v:.0f}" for k, v in r["entries"].items()))
            for row in r["top"]:
                print(f"     {row[2]:5.1f} % {row[1]:8d}  {row[0]}")
        out.append(r)
    return out


if __name__ == "__main__":
    main(sys.argv[1:])
