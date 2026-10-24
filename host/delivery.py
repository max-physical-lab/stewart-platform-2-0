"""The F5 delivery chatter, measured on the machine model (host/plan.py's
chatter budget reads it): `uv run python -m host.delivery` -> web/assets/delivery.json.

With F5 acc = 0 every frame steps a drive's reference, and the cascade
answers its distance from where the shaft follows: α_cmd = KV·(KP·(r − θ) − θ̇).
Frames applied evenly, one a host tick, make a band of ω/rate: the even-step
ripple KV·KP·ω/(2·rate) (lumped drives reproduce it). On the machine the
frames go through USB (host/usb.py), the G474's delivery (host/fwsend.py:
locked to each drive's tick, the reference holds one tick or, at the
pattern's gap, two; the old timer design, one frame overwritten, the next
held two ticks and the timer beating with the ticks, is `delivery="timer"`),
the CAN buses (balance/can.py) and each drive's own tick (reads take ticks
too, balance/drive.py). No closed form holds every term (a hand composition
both double-counted and missed some), so it is measured: the live machine
(clocked drives, G474, USB) runs a 1 Hz yaw sweep (~330 RPM peak) for
SECONDS at each of PHASES G474 timer phases over a host period (the
crystal's ±50 ppm sweeps them all in ~25 s), for each of SEEDS draws of the
drives' clocks (their ticks' phases and rates); the ripple is α_cmd less its
WINDOW mean (the trajectory's own content is ≤ 5 Hz; a 5 ms mean hid the
50–200 Hz the timing beats into) per motor rad/s, where the motors run above
half their peak. Stored: the worst phase's peak as `spread` s, the band
beyond the even step it amounts to (coefficient = KV·KP·(1/rate + spread)/2),
so a servo refit rescales it. USB's rare hiccups (LATE, a late PC tick, a
lost frame: ASSUMED 1e-3 a frame) are left out: they pile frames up and the
drives saturate for a tick or two. A run whose drives reach their ceiling
is refused (a clipped α would read low). Every timing term is ASSUMED or
from one bench drive; real frame arrivals are unmeasured (servo42d-model
K1/K7). `timing()` holds every term the measurement reads — the model's
constants, the servo fit, and the files the plant is built from (stewart.xml,
rig.json, servo.json, twin/materials.json: their hashes) — a change to any
makes the stored one stale; the code that measured it is recorded in
web/assets/provenance.json (source/provenance.py)."""

from __future__ import annotations

import argparse
import hashlib
import inspect
import json
from concurrent.futures import ProcessPoolExecutor
from contextlib import contextmanager
from pathlib import Path

import numpy as np

from balance import can, drive, f5slots
from balance.drive import TICK as DRIVE_TICK
from balance import multirate
from balance import plant as P
from balance.plant import ASSETS, Plant
from balance.servo import MACHINE_VDC, RPM_BUILT, load
from source import provenance
from space.cores import workers
from twin import materials

from . import fwplay, fwreads, fwsend, fwslots, usb
from .firmware import QUIET
from .firmware import TICK as FW_TICK
from .host import Follow, Host
from .machine import DRIFT, READ_HZ, XTAL, SimMachine, machine_clocks, wired
from .rate import RATE as HOST_RATE
from .runner import Runner

OUT = ASSETS / "delivery.json"
RATE = round(HOST_RATE)  # the host's tick (host/rate.py), integral as delivery.json has always had it
PHASES = 16
SEEDS = (1, 2, 3)  # the drives' clock draws (machine_clocks); the live tests hold out 4
SECONDS = 2.5
SKIP = 0.5  # s: the start (the host's first move from rest)
F5_RPM = RPM_BUILT  # the F5 speed field, as the live session's as built (host/machine.py; SP2_RPM_MAX's what-if moves the
# live field, not this measurement: its ~330 RPM sweep never reaches the field)
WINDOW = 200  # plant steps (20 ms)
FILES = (ASSETS / "stewart.xml", ASSETS / "rig.json", ASSETS / "servo.json", materials.PATH)  # the plant's


def _source(fn) -> str:
    """A function's source, hashed: its rule is a term (the F5 rounding: changing it makes the measurement stale)."""
    return hashlib.sha256(inspect.getsource(fn).encode()).hexdigest()[:16]


def timing(**fw) -> dict:
    """The model terms the measurement depends on (`fw`: the delivery, host/fwsend.py;
    none: the G474's own): a change makes it stale."""
    p, _ = load()
    send = {"fw": {k: fw[k] for k in sorted(fw)}, "play": [fwplay.RISE, fwplay.QUAD, fwplay.HOLD],
            "tick": [fwplay.REPLY_C, fwplay.WINDOW, fwplay.SPAN, fwplay.LOCK_N, fwplay.LOCK_ERR, fwplay.LOST,
                     fwplay.STALE],
            "send": [fwsend.PATTERN, fwsend.LAG, fwslots.AIM, fwslots.REPLY_GUARD, fwslots.LATE_GUARD, fwslots.STAGGER,
                     fwsend.QUANT, f5slots.ABS_AXIS, _source(f5slots.quant.py_func)]}
    return {"rate": RATE, "delivery": send, "latency": list(usb.LATENCY), "tick_jitter": usb.TICK_JITTER, "fw_tick": FW_TICK,
            "quiet": QUIET, "xtal": XTAL, "drive_tick": DRIVE_TICK, "drift": DRIFT, "read_hz": READ_HZ,
            "can": [can.RATE, can.STUFF, [list(x) for x in can.PAIRS]],
            "drive": [drive.SERVICE, drive.BENCH_SERVE, drive.RX_DEPTH, drive.WRITE],
            "reads": [list(fwreads.ROTATION), fwreads.REPLY, fwreads.NO_REPLY],
            "protocol": [PHASES, list(SEEDS), SECONDS, SKIP, F5_RPM, WINDOW],
            "servo": {k: p[k] for k in sorted(p)}, "vdc": MACHINE_VDC, "files": provenance.digests(FILES),
            "plant": {"macro": P.MACRO_DEFAULT, **{multirate.NAMES[k]: v for k, v in multirate.DEFAULTS.items()}}}


@contextmanager
def quiet_usb():
    """USB without its rare hiccups (LATE, a late PC tick, DROP)."""
    saved = usb.LATE, usb.TICK_LATE, usb.DROP
    usb.LATE, usb.TICK_LATE, usb.DROP = (0.0, *saved[0][1:]), (0.0, *saved[1][1:]), 0.0
    try:
        yield
    finally:
        usb.LATE, usb.TICK_LATE, usb.DROP = saved


class _Stepwise(Plant):
    batches = False  # pyright: ignore[reportAssignmentType]  # the property as a constant (RecordedPlant's too); the runner hands it one step a call: `recorded` sees each (mech/machine.py's RecordedPlant)


def ripple(phase: float | None, seed: int = 1, live: bool = True, **fw) -> np.ndarray:
    """|α_cmd − its WINDOW mean| per motor rad/s where the motors run above half
    their peak: the live machine with its G474 timer at `phase` (of a tick;
    None: as drawn), its delivery `fw` (host/fwsend.py; none: the G474's own),
    or lumped drives (live=False: every frame on its own step)."""
    rng = np.random.default_rng(seed)
    clocks, tim = machine_clocks(rng)
    if phase is not None:
        tim = (tim[0], phase * FW_TICK)
    p = _Stepwise(None, clocks=clocks if live else None, macro=P.MACRO_DEFAULT)  # the live plant, each step recorded
    m, link = wired(p, tim, rng, speed=F5_RPM, **fw) if live else (SimMachine(p, speed=F5_RPM, **fw), None)
    host = Host(p.rig, RATE)
    run = Runner(host, m, link=link)
    host.mode = Follow(lambda t: [0, 0, 0, 0, 0, 10 * (1 - np.cos(2 * np.pi * t))])
    alphas, shafts, step = [], [], p.step

    def recorded():
        step()
        alphas.append(list(p.alpha))
        shafts.append(p.drive["ratio"] * p.cranks()[1])  # the shafts now (in a macro: its prediction)
    p.step = recorded
    run.advance(p.t + SECONDS)
    if p.take_load().max() >= 0.999:
        raise RuntimeError(f"delivery: the drives reached their ceiling (phase {phase}, seed {seed}): α reads clipped")
    k = int(SKIP / p.servo_p["dt"])
    a, w = np.array(alphas)[k:], np.abs(np.array(shafts))[k:]
    kernel = np.ones(WINDOW) / WINDOW
    mean = np.array([np.convolve(c, kernel, mode="same") for c in a.T]).T
    rip, w = np.abs(a - mean)[WINDOW:-WINDOW], w[WINDOW:-WINDOW]
    fast = w > 0.5 * w.max()
    return rip[fast] / w[fast]


def _run(task: tuple) -> dict:
    seed, k, *fw = task
    with quiet_usb():
        r = ripple(k / PHASES, seed, **(fw[0] if fw else {}))
    return {"seed": seed, "phase": k / PHASES, "max": float(r.max()), "p999": float(np.quantile(r, 0.999))}


def measure(n: int = 1, **fw) -> dict:
    """Over SEEDS × PHASES, the delivery `fw` (host/fwsend.py; none: the G474's own)."""
    p, _ = load()
    kvkp = p["kv"] * p["kp"]
    with ProcessPoolExecutor(n) as ex:
        per = list(ex.map(_run, [(s, k, fw) for s in SEEDS for k in range(PHASES)]))
    peak = max(x["max"] for x in per)
    return {"spread": 2 * peak / kvkp - 1 / RATE, "peak": peak, "kvkp": kvkp, "even": kvkp / (2 * RATE),
            "runs": per, "timing": timing(**fw), "source": "host/delivery.py"}


def spread(path: Path = OUT) -> float:
    """s: the measured band beyond the even step; refuses a missing or stale measurement."""
    if not path.exists():
        raise RuntimeError(f"no {path.parent.name}/{path.name}: run `uv run python -m host.delivery`")
    js = json.loads(path.read_text())
    if js["timing"] != json.loads(json.dumps(timing())):
        raise RuntimeError(f"{path.name} is stale (the timing model changed): run `uv run python -m host.delivery`")
    return js["spread"]


def check_rate(rate: float) -> None:
    """The host's tick must be the one the delivery was measured at: its chatter budget (host/plan.py) rests on
    it, so any other rate has no machine (the rigid model, mech.sim --rigid, takes any)."""
    if rate != RATE:
        raise ValueError(f"host rate {rate} Hz: the delivery was measured at {RATE} Hz only "
                         f"(web/assets/delivery.json): rerun `uv run python -m host.delivery` at the new rate first")


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("-j", "--workers", type=int, default=None, help="default: space/cores.py")
    ap.add_argument("-o", "--out", type=Path, default=OUT)
    a = ap.parse_args()
    if a.workers is not None and a.workers < 1:
        ap.error("--workers: at least 1")
    js = measure(a.workers or workers())
    a.out.write_text(json.dumps(js, indent=1))
    if a.out == OUT:  # the asset: who measured it
        provenance.record("delivery.json", "host.delivery", "npm run delivery", ["host/delivery.py"], FILES,
                          js["timing"])
    print(json.dumps(js, indent=1))


if __name__ == "__main__":
    main()
